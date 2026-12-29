// state: `setup` changes $D018 and restarts the program with `JMP start`; the entry must join
// that state with the post-boot one, so the BNE can go either way
BasicUpstart2(start)
start:  lda $d018
        cmp #$15
        bne again
        jsr setup
        rts
again:  inc $d020
        rts
setup:  lda #$17
        sta $d018
        jmp start
