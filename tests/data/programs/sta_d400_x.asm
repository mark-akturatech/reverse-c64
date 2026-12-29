// memory_roles: a mirror of a VIC register, SID voice registers by an index set, colour RAM,
// the screen, and a sprite pointer slot that names a shape in the image
BasicUpstart2(start)
start:  lda #1
        sta $d040          // a mirror of $D000 (SP0X)
        lda $dc01
        and #3
        tax
        lda voice,x
        tax
        lda #$11
        sta $d400,x        // X in {0, 7, 14}: three frequency-low registers
        lda #7
        sta $d800
        lda #$20
        sta $0400
        lda #(sprite / 64)
        sta $07f8
        rts
voice:  .byte 0, 7, 14, 0
        .align 64
sprite: .fill 63, $ff
        .byte 0
