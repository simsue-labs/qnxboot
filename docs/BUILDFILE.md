# The buildfile, line by line

An IFS buildfile is a small program: a list of directives and files that
`mkifs` turns into a bootable image. This is the file qnxboot renders from
`buildfile.in` and saves as `build/buildfile`, so you can always read what was
actually built.

```
[search=/path/to/build:/path/to/qnx800/target/qnx/x86_64:.../x86_64/boot/sys:...]
[+dupignore]
[+optional]
[uid=0 gid=0 dperms=0555 perms=0555]
[image=64m]

[virtual=x86_64,multiboot] boot = {
    startup-x86 -D8250..115200 -zz
    PATH=/proc/boot
    LD_LIBRARY_PATH=/proc/boot
    [+keeplinked uid=0 gid=0 perms=0700] LDQNX=/proc/boot/ldqnx-64.so.2 \
        CONFIG_PATH=/proc/boot procnto-smp-instr -mr -d 0777 -u 0777
}

[+script] startup-script = {
    /proc/boot/qnxkit_agent
}

usr/lib/ldqnx-64.so.2
lib/libc.so
dev/.keep
usr/bin/qnxkit_agent
```

## Directives

### `[search=...]`

Where `mkifs` looks for host files named later in the buildfile. Order matters;
the first hit wins. qnxboot puts the project's `build/` directory first (that is
where `qcc` wrote `usr/bin/<app>`), then the SDP's target directories.

If a file is not found here, the entry is either dropped (with `[+optional]`) or
the build fails — see [`DIAGNOSTICS.md`](DIAGNOSTICS.md#missing-utility).

### `[+dupignore]`

Ignore duplicate entries instead of failing. Handy when several lines resolve
to the same target path.

### `[+optional]`

Missing host files are warnings, not errors. Convenient, and dangerous: with a
wrong `[search=]` you get an image that boots and cannot start your program.
qnxboot compensates by scanning the `mkifs -v` output for
`Warning: Host file 'usr/bin/<app>' missing` and failing the build.

### `[uid=0 gid=0 dperms=0555 perms=0555]`

Ownership and permissions for the entries that follow: `dperms` for directories,
`perms` for files. `0555` makes everything readable and executable, nothing
writable — the image is read-only anyway.

### `[image=64m]`

The size of the image filesystem. `mkifs` needs a ceiling for the filesystem
header; 64 MB is generous for a test image of ~2.4 MB.

### `[virtual=x86_64,multiboot] boot = { ... }`

The boot container. `virtual` tells `mkifs` this is not a filesystem dump but a
boot image for the given CPU and boot protocol. **`multiboot` is what makes
`qemu-system-x86_64 -kernel image.ifs` work**; without it you get an image that
only a disk IPL can start.

Inside the braces, in order:

1. **The startup program.** `startup-x86` initialises the CPU, memory and debug
   console, then loads the kernel.
   - `-D8250..115200` — debug/serial channel: an 8250-compatible UART at the
     default port, default register shift, **115200 baud**. This is the line
     that decides where your console goes; QEMU's `-nographic` maps it to stdio.
   - `-zz` — clock source selection: skip the LAPIC, use the HPET when
     available and fall back to the 8254. (`-z` would force the 8254.)
2. **Environment for the kernel**, here `PATH` and `LD_LIBRARY_PATH` pointing at
   `/proc/boot`, so a dynamically linked program can find its libraries.
3. **The kernel line.** `LDQNX=/proc/boot/ldqnx-64.so.2` and
   `CONFIG_PATH=/proc/boot` are environment for `procnto`, then the executable:
   `procnto-smp-instr` — the SMP, instrumented microkernel + process manager.
   `-mr -d 0777 -u 0777` are the option group used by this minimal-boot recipe;
   each is documented under `procnto` in the QNX Utilities Reference.

   `[+keeplinked …]` keeps the kernel's symbol file in the image
   (`procnto-smp-instr.sym`), which is what turns a fault dump into a readable
   stack. Worth the space in a test image.

### `[+script] startup-script = { ... }`

The first thing that runs in user space. `mkifs` turns the block into a script
stored in the image; `procnto` starts it as PID 1's first child.

**There is no shell here.** Each line is executed directly, so:

```
echo hello            # needs /proc/boot/echo in the image
/proc/boot/app        # always works if the file is there
```

A missing program produces `Unable to start "…" (2)` and the boot **continues** —
silently, if it was the only line. That is the single most common way a QNX test
image "boots fine" and tests nothing.

If the block is missing entirely, `procnto` reports
`bootimage: unable to find startup script` and faults.

### File entries

```
usr/lib/ldqnx-64.so.2     # the dynamic loader (dynamic builds)
lib/libc.so               # C library (dynamic builds)
dev/.keep                 # makes /dev a real directory for resource managers
usr/bin/qnxkit_agent      # your program
```

Paths are relative to the image root; the left side is used as-is. A file can
also be renamed in the image:

```
proc/boot/app=/absolute/host/path/to/app
```

Static programs (`qcc -static`) do not need the loader or `libc.so`; the
`[+optional]` directive lets the same buildfile serve both.

## Common edits

| goal | change |
|---|---|
| console to a different UART/baud | `startup-x86 -D8250.3f8^0.9600` |
| force the 8254 clock source | `-z` instead of `-zz` |
| single-CPU kernel | `procnto-instr` instead of `procnto-smp-instr` |
| add a serial driver | `usr/bin/devc-ser8250` + an `[+script]` line starting it |
| include a second binary | add another line under the file list |
| ship a config file | `etc/app.conf` as a file entry (keep it read-only) |
| smaller image | drop the `.sym`, use static linking, `[image=8m]` |

## Validating a buildfile without booting

```bash
mkifs -v buildfile out.ifs
```

`-v` lists every entry with its offset, size and source. Two things to check:

1. no `Warning: Host file '…' missing` lines;
2. every path you expect under `proc/boot/` appears.

qnxboot parses that same output, which is how it catches a binary that
`[+optional]` dropped.
