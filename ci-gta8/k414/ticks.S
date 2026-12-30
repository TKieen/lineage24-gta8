/* SPDX-License-Identifier: MIT
 * AArch64 static executable. read CNTVCT around dependent integer operations.
 * Stdout = 3 little-endian u64 words: timer Hz, elapsed ticks, final sum.
 * NO PMU, kernel API changes, file operations, or elevated privileges.
 */
.text
.global _start
.type _start, %function
_start:
    sub sp, sp, #32
    mov x4, #0
    mov x5, #0x20000
    isb
    mrs x6, cntfrq_el0
    isb
    mrs x7, cntvct_el0
    isb
    .p2align 6
1:
    .rept 256
    add x4, x4, #1
    .endr
    subs x5, x5, #1
    b.ne 1b
    isb
    mrs x9, cntvct_el0
    isb
    sub x9, x9, x7
    stp x6, x9, [sp]
    str x4, [sp, #16]
    mov x0, #1
    mov x1, sp
    mov x2, #24
    mov x8, #64
    svc #0
    cmp x0, #24
    cset x0, ne
    mov x8, #93
    svc #0
.size _start, .-_start
.section .note.GNU-stack,"",%progbits
