// state: a screen walk by rows. The pointer's low byte steps by 40 each pass and the high byte
// steps only when that add carries (`BCC` / `INC`), so neither byte alone has a walk: the pair
// has one. Over 25 passes from `$0400` it holds `$0400 + 40*i`, and the store, with Y in
// 0..39, reaches the 1000 screen cells and nothing else. X counts down from 25 to 0, so after
// the loop the pointer is exactly `$07E8`.
BasicUpstart2(start)
start:  lda #$00
        sta $fb
        lda #$04
        sta $fc
        ldx #25
row:    ldy #0
        lda #$20
store:  sta ($fb),y
        iny
        cpy #40
        bne store
        clc
        lda $fb
        adc #40
        sta $fb
        bcc next
        inc $fc
next:   dex
        bne row
after:  rts
