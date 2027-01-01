// neighbours in memory that are no low and high half of one number: three places in a row, each
// the last one and a distance (`x1`-`x3`), copied to the chip by way of two zero page cells.
BasicUpstart2(start)
.label sx = $12
.label sy = $13
start:  sei
loop:   jsr place
        jsr steps
        jmp loop
place:  lda $d012
        sec
        sbc #$01
        sta x1
        sbc #$07
        sta x2
        adc #$0d
        sta x3
        rts
steps:  lda x1
        sta sx
        lda x2
        sta sy
        lda sx
        sta $d000
        lda sy
        sta $d001
        rts
x1:     .byte 0
x2:     .byte 0
x3:     .byte 0
