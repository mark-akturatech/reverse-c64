// KB snippet line-drawing/bresenham-inner-loop-with-patched-inx-dex-and-iny-dey, converted to
// KickAssembler (label colons, `//` comments). Harness: the patched delta and end operands set,
// a call with the start point, `steep` an RTS, and the plot tables the excerpt reads.
BasicUpstart2(start)
.label plot_lo = $fb
.label plot_hi = $fc
start:  lda #24
        sta t_y_1+1
        lda #100
        sta to_x+1
        ldx #0
        ldy #0
        lda #80
        jsr d_y
        rts
steep:  rts
d_y:    cmp #0
        bcc steep

        sta t_x_1+1
        lsr
        sta errx+1
loopx:
        clc                 // needed, as previous cmp could set carry.
        lda x_char,y
        adc y_char_lo,x
        sta plot_lo
        lda y_char_hi,x
        sta plot_hi

        lda x_pixel_char,y
        ora (plot_lo),y
        sta (plot_lo),y

errx:   lda #$00
        sec
t_y_1:  sbc #0
        bcs skip3

t_x_1:  adc #0
incx1:  inx
skip3:  sta errx+1

incy1:  iny
to_x:   cpy #0
        bne loopx
        rts
x_char:       .fill 256, (floor(i / 8) * 8) & $ff
y_char_lo:    .fill 256, <($2000 + floor(i / 8) * 320 + (i & 7) + $20)
y_char_hi:    .fill 256, >($2000 + floor(i / 8) * 320 + (i & 7))
x_pixel_char: .fill 256, $80 >> (i & 7)
