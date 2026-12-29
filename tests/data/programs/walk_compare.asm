// state: two walks of a pointer's high byte, each with X counting up. The first loop leaves
// on a compare with a constant: X is 0..3 in it, so the high byte is `$04-$07`. The second
// leaves on a compare with a cell nothing knows (a timer): its count has no bound, so the high
// byte stays unknown and the store reaches every cell.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        sta $fd
        lda #$04
        sta $fc
        sta $fe
        lda #$20
        ldy #$00
        ldx #$00
first:  sta ($fb),y
        inc $fc
        inx
        cpx #$04
        bne first
        ldx #$00
second: sta ($fd),y
        inc $fe
        inx
        cpx $dc04
        bne second
after:  rts
