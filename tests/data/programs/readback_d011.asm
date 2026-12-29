// state: $D011 bit 7 is the raster line's bit 8, live on a read, so BMI can go either way
BasicUpstart2(start)
start:  lda #$1b
        sta $d011
        lda $d011
        bmi high
        inc $d020
        rts
high:   dec $d020
        rts
