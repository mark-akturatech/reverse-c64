// show: a routine that masks the CIA interrupts and enables the raster interrupt
BasicUpstart2(start)
start:  jsr setup
        rts
setup:  sei
        lda #$7f
        sta $dc0d
        lda #$01
        sta $d01a
        cli
        rts
