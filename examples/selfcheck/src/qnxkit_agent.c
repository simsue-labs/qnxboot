/*
 * qnxboot self-check agent (qnxkit)
 *
 * Runs inside a QNX 8.0 image built by `mkifs` and prints one machine-readable
 * record per probe to the console, so a host-side CI job can turn a "black
 * screen boot" into a pass/fail report.
 *
 * Record format (single line, key=value, no spaces in values):
 *   QNXKIT 1 probe=<name> status=ok|fail|skip [k=v ...]
 *   QNXKIT 1 summary status=OK|FAIL total=N passed=N failed=N skipped=N elapsed_ms=..
 *
 * Copyright (c) 2026 SIMSUE Labs. MIT licensed.
 */
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <sched.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/iofunc.h>   /* first: defines RESMGR_OCB_T = iofunc_ocb_t */
#include <sys/dispatch.h>
#include <sys/neutrino.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

#define QNXKIT_VERSION "1.1.0"
#define AGENT_NAME "qnxkit_agent"

static int g_passed, g_failed, g_skipped;

static double now_ms(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6;
}

static void result(const char *probe, const char *status, const char *fmt, ...)
{
    va_list ap;
    if (!strcmp(status, "ok")) g_passed++;
    else if (!strcmp(status, "skip")) g_skipped++;
    else g_failed++;

    printf("QNXKIT 1 probe=%s status=%s", probe, status);
    if (fmt) {
        fputc(' ', stdout);
        va_start(ap, fmt);
        vfprintf(stdout, fmt, ap);
        va_end(ap);
    }
    fputc('\n', stdout);
    fflush(stdout);
}

/* ------------------------------------------------------------------ boot */
static const char *g_argv0 = "unknown";

static void probe_boot(void)
{
    result("boot", "ok", "agent=%s version=%s image=%s", AGENT_NAME, QNXKIT_VERSION, g_argv0);
}

/* ----------------------------------------------------------------- uname */
static void probe_uname(void)
{
    struct utsname u;
    if (uname(&u) == -1) {
        result("uname", "fail", "errno=%d detail=uname", errno);
        return;
    }
    /* keep values space-free */
    char sys[257], rel[257], ver[257], mach[257];
    snprintf(sys, sizeof sys, "%s", u.sysname);
    snprintf(rel, sizeof rel, "%s", u.release);
    snprintf(ver, sizeof ver, "%s", u.version);
    snprintf(mach, sizeof mach, "%s", u.machine);
    for (char *p = ver; *p; p++) if (*p == ' ') *p = '_';
    result("uname", "ok", "sysname=%s release=%s version=%s machine=%s",
           sys, rel, ver, mach);
}

/* ------------------------------------------------------------------- smp */
static void probe_smp(void)
{
    long onl = sysconf(_SC_NPROCESSORS_ONLN);
    long conf = sysconf(_SC_NPROCESSORS_CONF);
    if (onl < 1) {
        result("smp", "fail", "online=%ld configured=%ld", onl, conf);
        return;
    }
    result("smp", "ok", "online=%ld configured=%ld", onl, conf);
}

/* ----------------------------------------------------------------- clock */
static void probe_clock(void)
{
    struct timespec a, b, req, rem;
    req.tv_sec = 0;
    req.tv_nsec = 20 * 1000 * 1000; /* 20 ms */

    clock_gettime(CLOCK_MONOTONIC, &a);
    if (nanosleep(&req, &rem) == -1) {
        result("clock", "fail", "errno=%d detail=nanosleep", errno);
        return;
    }
    clock_gettime(CLOCK_MONOTONIC, &b);

    double slept = (b.tv_sec - a.tv_sec) * 1000.0 + (b.tv_nsec - a.tv_nsec) / 1e6;
    if (slept < 15.0 || slept > 200.0) {
        result("clock", "fail", "sleep_ms_requested=20.0 sleep_ms_actual=%.1f", slept);
        return;
    }
    result("clock", "ok", "req_ms=20.0 actual_ms=%.1f clock=CLOCK_MONOTONIC", slept);
}

/* ------------------------------------------------------------------- ipc */
struct ipc_msg {
    int cmd;
    long seq;
    char tag[16];
};

static volatile int g_ipc_stop = 0;
static int g_ipc_chid = -1;

static void *ipc_server(void *arg)
{
    (void)arg;
    struct ipc_msg msg, reply;
    for (;;) {
        int rcvid = MsgReceive(g_ipc_chid, &msg, sizeof msg, NULL);
        if (rcvid <= 0) continue;
        reply = msg;
        MsgReply(rcvid, EOK, &reply, sizeof reply);
        if (msg.cmd == 0) break;
    }
    return NULL;
}

static void probe_ipc(void)
{
    const int n = 2000;
    struct ipc_msg msg, reply;
    pthread_t srv;

    g_ipc_chid = ChannelCreate(0);
    if (g_ipc_chid < 0) {
        result("ipc", "fail", "step=ChannelCreate errno=%d", errno);
        return;
    }
    int coid = ConnectAttach(0, 0, g_ipc_chid, _NTO_SIDE_CHANNEL, 0);
    if (coid < 0) {
        result("ipc", "fail", "step=ConnectAttach errno=%d", errno);
        ChannelDestroy(g_ipc_chid);
        return;
    }
    if (pthread_create(&srv, NULL, ipc_server, NULL) != EOK) {
        result("ipc", "fail", "step=pthread_create errno=%d", errno);
        return;
    }

    memset(&msg, 0, sizeof msg);
    strcpy(msg.tag, "qnxkit");
    msg.cmd = 1;

    double t0 = now_ms();
    double worst = 0.0;
    int bad = 0;
    for (int i = 0; i < n; i++) {
        msg.seq = i;
        double s = now_ms();
        int sts = MsgSend(coid, &msg, sizeof msg, &reply, sizeof reply);
        double e = now_ms();
        if (sts != EOK || reply.seq != i) bad++;
        if (e - s > worst) worst = e - s;
    }
    double total = now_ms() - t0;

    /* graceful stop: cmd 0 makes the server leave its loop */
    msg.cmd = 0;
    MsgSend(coid, &msg, sizeof msg, &reply, sizeof reply);
    pthread_join(srv, NULL);
    ConnectDetach(coid);
    ChannelDestroy(g_ipc_chid);

    if (bad) {
        result("ipc", "fail", "msgs=%d bad=%d", n, bad);
        return;
    }
    result("ipc", "ok", "msgs=%d rtt_us_avg=%.2f rtt_us_max=%.2f total_ms=%.2f sync=MsgSend",
           n, total * 1000.0 / n, worst * 1000.0, total);
}

/* --------------------------------------------------------------- pthread */
static pthread_mutex_t g_lock = PTHREAD_MUTEX_INITIALIZER;
static long g_counter = 0;

static void *counter_worker(void *arg)
{
    int iters = *(int *)arg;
    for (int i = 0; i < iters; i++) {
        pthread_mutex_lock(&g_lock);
        g_counter++;
        pthread_mutex_unlock(&g_lock);
    }
    return NULL;
}

static void probe_pthread(void)
{
    pthread_t t[2];
    int iters = 50000;
    double t0 = now_ms();
    for (int i = 0; i < 2; i++)
        if (pthread_create(&t[i], NULL, counter_worker, &iters) != EOK) {
            result("pthread", "fail", "step=pthread_create errno=%d", errno);
            return;
        }
    for (int i = 0; i < 2; i++) pthread_join(t[i], NULL);
    double ms = now_ms() - t0;
    long expect = (long)iters * 2;
    if (g_counter != expect) {
        result("pthread", "fail", "count=%ld expected=%ld", g_counter, expect);
        return;
    }
    result("pthread", "ok", "threads=2 iterations=%d count=%ld ms=%.1f mutex=1",
           iters, g_counter, ms);
}

/* ------------------------------------------------------------------- mem */
static void probe_mem(void)
{
    const size_t len = 8u * 1024 * 1024;
    unsigned char *p = malloc(len);
    if (!p) {
        result("mem", "fail", "step=malloc bytes=%zu", len);
        return;
    }
    double t0 = now_ms();
    memset(p, 0xa5, len);
    unsigned long sum = 0;
    for (size_t i = 0; i < len; i += 4096) sum += p[i];
    double ms = now_ms() - t0;
    free(p);
    result("mem", "ok", "bytes=%zu mbps=%.0f checksum_ok=%d",
           len, (len / (1024.0 * 1024.0)) / (ms / 1000.0), sum == 0xa5ul * (len / 4096));
}

/* ------------------------------------------------------------------- ifs */
static void probe_ifs(void)
{
    struct stat st;
    if (stat("/proc/boot", &st) == -1) {
        result("ifs", "fail", "mount=/proc/boot errno=%d", errno);
        return;
    }
    if (stat("/proc/boot/" AGENT_NAME, &st) == -1) {
        result("ifs", "fail", "mount=/proc/boot artifact=" AGENT_NAME " errno=%d", errno);
        return;
    }
    result("ifs", "ok", "mount=/proc/boot artifact=" AGENT_NAME " size=%lld", (long long)st.st_size);
}

/* ---------------------------------------------------------------- resmgr */
/*
 * A tiny read-only resource manager. Its only job is to prove that the
 * image can register a device path and serve open()/read() through the
 * Neutrino dispatch layer -- the part of QNX that a boot smoke test usually
 * cannot see.
 */
static char g_resmgr_path[64];
static char g_resmgr_buf[160];

static int resmgr_read(resmgr_context_t *ctp, io_read_t *msg, RESMGR_OCB_T *ocb)
{
    int sts;
    if ((sts = iofunc_read_verify(ctp, msg, ocb, NULL)) != EOK) return sts;
    if (msg->i.nbytes == 0) return EOK;

    int n = snprintf(g_resmgr_buf, sizeof g_resmgr_buf,
                     "qnxkit path=%s probes_passed=%d probes_failed=%d probes_skipped=%d\n",
                     g_resmgr_path, g_passed, g_failed, g_skipped);
    if (ocb->offset >= n) {
        _IO_SET_READ_NBYTES(ctp, 0);
        return _RESMGR_PTR(ctp, g_resmgr_buf, 0);
    }
    int len = n - (int)ocb->offset;
    if ((unsigned)len > msg->i.nbytes) len = msg->i.nbytes;
    _IO_SET_READ_NBYTES(ctp, len);
    void *p = g_resmgr_buf + ocb->offset;
    ocb->offset += len;
    return _RESMGR_PTR(ctp, p, len);
}

static void *resmgr_thread(void *arg)
{
    dispatch_t *dpp = arg;
    dispatch_context_t *ctp = dispatch_context_alloc(dpp);
    for (;;) {
        if (!(ctp = dispatch_block(ctp))) break;
        dispatch_handler(ctp);
    }
    return NULL;
}

static void probe_resmgr(void)
{
    static dispatch_t *dpp;
    static resmgr_attr_t attr;
    static resmgr_connect_funcs_t cfuncs;
    static resmgr_io_funcs_t iofuncs;
    static iofunc_attr_t ioattr;
    pthread_t tid;
    struct stat st;
    const char *path = (stat("/dev", &st) == 0) ? "/dev/qnxkit" : "/qnxkit";

    dpp = dispatch_create();
    if (!dpp) {
        result("resmgr", "fail", "step=dispatch_create errno=%d", errno);
        return;
    }
    memset(&attr, 0, sizeof attr);
    attr.nparts_max = 1;
    attr.msg_max_size = 1024;
    iofunc_func_init(_RESMGR_CONNECT_NFUNCS, &cfuncs, _RESMGR_IO_NFUNCS, &iofuncs);
    iofunc_attr_init(&ioattr, S_IFCHR | 0444, NULL, NULL);
    iofuncs.read = resmgr_read;

    /* _RESMGR_FLAG_SELF lets this process open its own resmgr; without it the
     * lookup legitimately returns ENOENT when a server opens its own path. */
    errno = 0;
    if (resmgr_attach(dpp, &attr, path, _FTYPE_ANY, _RESMGR_FLAG_SELF,
                      &cfuncs, &iofuncs, &ioattr) < 0) {
        result("resmgr", "fail", "step=resmgr_attach path=%s errno=%d", path, errno);
        return;
    }
    if (pthread_create(&tid, NULL, resmgr_thread, dpp) != EOK) {
        result("resmgr", "fail", "step=dispatch_thread errno=%d", errno);
        return;
    }

    /* The dispatch thread must be running before the self-open below,
     * otherwise open() would wait forever for its own connect message. */
    errno = 0;
    int fd = open(path, O_RDONLY);
    if (fd < 0) {
        result("resmgr", "fail", "path=%s step=open errno=%d", path, errno);
        return;
    }
    char buf[160];
    memset(buf, 0, sizeof buf);
    errno = 0;
    int n = read(fd, buf, sizeof buf - 1);
    close(fd);
    if (n <= 0 || strncmp(buf, "qnxkit", 6) != 0) {
        result("resmgr", "fail", "path=%s step=read n=%d errno=%d", path, n, errno);
        return;
    }
    result("resmgr", "ok", "path=%s read_bytes=%d dispatch=1 self_open=1", path, n);
}

/* ----------------------------------------------------------------- sched */
static void probe_sched(void)
{
    int policy;
    struct sched_param sp;
    if (pthread_getschedparam(pthread_self(), &policy, &sp) != EOK) {
        result("sched", "skip", "step=pthread_getschedparam errno=%d", errno);
        return;
    }
    result("sched", "ok", "policy=%d priority=%d", policy, sp.sched_priority);
}

int main(int argc, char **argv)
{
    (void)argc;
    if (argc > 0 && argv[0]) g_argv0 = argv[0];
    setvbuf(stdout, NULL, _IOLBF, 0);
    double t0 = now_ms();

    probe_boot();
    probe_uname();
    probe_smp();
    probe_clock();
    probe_ipc();
    probe_pthread();
    probe_mem();
    probe_ifs();
    probe_resmgr();
    probe_sched();

    double elapsed = now_ms() - t0;
    printf("QNXKIT 1 summary status=%s total=%d passed=%d failed=%d skipped=%d elapsed_ms=%.1f\n",
           g_failed ? "FAIL" : "OK",
           g_passed + g_failed + g_skipped, g_passed, g_failed, g_skipped, elapsed);
    fflush(stdout);
    return g_failed ? 1 : 0;
}
