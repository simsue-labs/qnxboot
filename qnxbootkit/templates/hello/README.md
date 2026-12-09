# hello - a qnxboot starter project

```sh
qnxboot test
```

`src/hello.c` prints one `QNXKIT 1 probe=...` line and a summary. The buildfile
is rendered from `buildfile.in`; `qnxboot build` compiles with `qcc` and packs
the image with `mkifs`, and `qnxboot run` boots it in QEMU and reads the
serial console.

Next steps: the qnxboot codelab (`docs/CODELAB.md` in the qnxboot repository)
walks from this file to the full self-check agent: IPC, threads, a resource
manager, and the failures each probe catches.
