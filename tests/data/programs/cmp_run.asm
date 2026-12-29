// behaviour comparison: a program that needs no ROM (they are banked out, its raster
// interrupt comes through $FFFE) and shows a main-loop counter on the screen and a frame
// counter in colour RAM and the border
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #$7f
        sta $dc0d
        lda $dc0d
        lda #$01
        sta $d01a
        sta $d019
        cli
main:   inc count
        lda count
        sta $0400
        jmp main
irq:    pha
        inc $d020
        inc frames
        lda frames
        sta $d800
        lda #$01
        sta $d019
        pla
        rti
count:  .byte 0
frames: .byte 0
