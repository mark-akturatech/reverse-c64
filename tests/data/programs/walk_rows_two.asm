// state: a screen and its colour RAM walked by rows together. One add steps the screen
// pointer's low byte by 40; the colour pointer's low byte is given the same value (`STA $fd`),
// and both high bytes step on the same carry (`BCC` / `INC $fc` / `INC $fe`). Over 25 passes
// the screen store reaches `$0400-$07E7` and the colour store `$D800-$DBE7`, and nothing else;
// X counts down from 25 to 0, so after the loop the pointers are `$07E8` and `$DBE8`.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        sta $fd
        lda #$04
        sta $fc
        lda #$d8
        sta $fe
        ldx #25
row:    ldy #0
cell:   lda #$20
screen: sta ($fb),y
        lda #$01
colour: sta ($fd),y
        iny
        cpy #40
        bne cell
        clc
        lda $fb
        adc #40
        sta $fb
        sta $fd
        bcc next
        inc $fc
        inc $fe
next:   dex
        bne row
after:  rts
