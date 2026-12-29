// KB snippet line-drawing/line-drawing-along-x-with-an-error-accumulator, converted to
// KickAssembler (label colons, `//` comments). Harness: the endpoints and deltas, a call, and
// `plot` (a mark on the screen that keeps A).
BasicUpstart2(start)
start:     jsr dl00
           rts
dl00:      lda #$00        // 0 - dx
           sbc dx
           ldx x1
           ldy y1
           jsr plot
dl00a:     clc             // step in x
           inx             //  positive
           adc dy          //  until time
           bcc dl00b       //  to take a
           iny             //  positive
           sbc dx          //  step in y
dl00b:     jsr plot
           cpx x2
           bne dl00a
           rts
plot:      pha
           tya
           sta $0400,x
           pla
           rts
x1:        .byte 10
y1:        .byte 5
x2:        .byte 30
dx:        .byte 20
dy:        .byte 8
