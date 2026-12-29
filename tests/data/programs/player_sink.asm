// sinks: bytes read from buf flow into the SID, a charset copied to the active charset
// address gets the kind charset at its source, and a sprite pointer names a shape in the image
BasicUpstart2(start)
start:  ldx #24
play:   lda buf,x
        sta $d400,x
        dex
        bpl play
        ldx #0
chars:  lda font,x
        sta $3000,x
        inx
        bne chars
        lda #$1c           // charset at $3000
        sta $d018
        lda #(shape / 64)
        sta $07f8
        rts
buf:    .fill 25, i * 3
font:   .fill 256, 255 - i
        .align 64
shape:  .fill 64, $81
