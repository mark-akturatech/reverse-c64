// idioms: a three-voice player. `play` walks the voices and stores frequency and control
// through a pointer that takes the three SID voice bases
BasicUpstart2(start)
.label p = $fb
start:  jsr play
        jmp start
play:   ldx #2
voice:  lda base_lo,x
        sta p
        lda #$d4
        sta p+1
        ldy #0
        lda freq_lo,x
        sta (p),y
        iny
        lda freq_hi,x
        sta (p),y
        ldy #4
        lda #$11
        sta (p),y
        dex
        bpl voice
        rts
base_lo: .byte $00, $07, $0e
freq_lo: .byte $10, $20, $30
freq_hi: .byte $11, $21, $31
