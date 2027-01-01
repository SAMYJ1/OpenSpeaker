/* The model builder supplies constants.bin in the assembler's working directory. */
#ifdef __APPLE__
.section __TEXT,__const
.p2align 4
.globl _os_parameters
_os_parameters:
#else
.section .rodata
.p2align 4
.global os_parameters
os_parameters:
#endif
.incbin "constants.bin"
#ifndef __APPLE__
.section .note.GNU-stack,"",%progbits
#endif
