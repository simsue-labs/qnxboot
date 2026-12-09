# selfcheck - the reference qnxboot image

This project boots the `qnxkit` self-check agent, which is the guest half of
qnxboot. It is the image the [codelab](../../docs/CODELAB.md) builds step by step.

```sh
qnxboot -p examples/selfcheck test
```

Ten probes run inside the booted image and print machine-readable records:

| probe | what it proves |
|---|---|
| `boot` | the startup script ran this binary from the IFS |
| `uname` | the Neutrino kernel reports QNX 8.0 |
| `smp` | `sysconf(_SC_NPROCESSORS_ONLN)` matches the requested vCPUs |
| `clock` | `CLOCK_MONOTONIC` and `nanosleep()` behave |
| `ipc` | `ChannelCreate`/`ConnectAttach`/`MsgSend` round trip works |
| `pthread` | two threads share a mutex-protected counter |
| `mem` | 8 MiB malloc/memset/free round trip |
| `ifs` | `/proc/boot` is mounted and contains the binary |
| `resmgr` | `resmgr_attach` + self `open()`/`read()` through dispatch |
| `sched` | `pthread_getschedparam` reports the FIFO policy |

`resmgr` is allowed to skip: images without a `/dev` directory attach at
`/qnxkit` instead, and a kernel without path-manager abilities can refuse the
attach. Everything else must pass.
