// The BIT skip: `.byte $2C` hides the next two-byte instruction from the path above it.
// (control-flow-edges regression: both decodes are proven code)
BasicUpstart2(start)
start:  lda $dc00
        and #1
        beq one
        lda #2
        .byte $2c
one:    lda #5
        sta $d020
        jmp start
