/*
 * Minimal qnxboot guest: print one probe record and a summary, then exit.
 * The host reads these lines from the serial console and turns them into a
 * pass/fail report. Extend it with your own probes (see docs/CODELAB.md).
 */
#include <stdio.h>
#include <unistd.h>

int main(void)
{
    long cpus = sysconf(_SC_NPROCESSORS_ONLN);

    printf("QNXKIT 1 probe=hello status=ok cpus=%ld\n", cpus);
    printf("QNXKIT 1 summary status=OK total=1 passed=1 failed=0 skipped=0 elapsed_ms=0\n");
    fflush(stdout);
    return 0;
}
