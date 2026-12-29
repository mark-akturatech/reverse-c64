// machine state: an indexed store whose index is unknown reaches `base` to `base+255` and nothing
// else. `buf` starts off a page boundary, so no single mask of address bits covers its window
// without `marker` (or more than a bounded store may span); `marker` keeps its value.
BasicUpstart2(start)
start:  lda #$05
        sta marker
        ldx $dc01
        lda #0
        sta buf,x
after:  lda marker
        sta $d020
        rts
marker: .byte 0
        .fill 5, $ea
buf:    .fill 256, 0
