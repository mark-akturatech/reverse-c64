// routine shapes: `p1` and `p2` differ only in the absolute cells they read and write (one
// copy per player); `p3` is `p1` with one immediate changed
BasicUpstart2(start)
start:  jsr p1
        jsr p2
        jsr p3
        rts
p1:     lda x1
        clc
        adc #2
        sta x1
        cmp #40
        bcc p1_ok
        lda #0
        sta x1
p1_ok:  rts
p2:     lda x2
        clc
        adc #2
        sta x2
        cmp #40
        bcc p2_ok
        lda #0
        sta x2
p2_ok:  rts
p3:     lda x1
        clc
        adc #3
        sta x1
        cmp #40
        bcc p3_ok
        lda #0
        sta x1
p3_ok:  rts
x1:     .byte 0
x2:     .byte 0
