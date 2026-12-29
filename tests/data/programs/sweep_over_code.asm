// machine state: a sweep over a range is not taken to rewrite the code it could reach. The
// indexed store's window (`buf` to `buf+255`) holds the `JMP loop` below it; read through the
// sweep, the jump would have no target, the loop no back edge, and `flag` would be proven to
// stay $05 although every pass flips it (`flag` lies below the window).
BasicUpstart2(start)
flag:   .byte 0
buf:    .fill 8, 0
start:  lda #$05
        sta flag
loop:   ldx $dc01
        lda #0
        sta buf,x
        lda flag
        eor #$08
        sta flag
        jmp loop
