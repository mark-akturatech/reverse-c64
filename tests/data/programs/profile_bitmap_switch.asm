// run profile pictures: text mode until the raster interrupt has counted 30 frames, then
// bitmap mode and a call of `once`; the interrupt sets the border to the frame count, so no two frames look alike
BasicUpstart2(start)
start:  sei
        lda #$7f                // (the KERNAL's timer interrupt off: a raster-only program)
        sta $dc0d
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #1
        sta $d01a
        cli
wait:   lda count
        cmp #30
        bcc wait
        lda #$3b
        sta $d011
        jsr once
idle:   jmp idle
irq:    pha
        inc count
        lda count
        sta $d020
        asl $d019
        pla
        rti
once:   lda #0
        sta $d021
        rts
count:  .byte 0
