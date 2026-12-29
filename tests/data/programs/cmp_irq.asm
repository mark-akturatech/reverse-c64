// behaviour comparison: a raster interrupt through the RAM vector (KERNAL out) counts its
// entries in one cell while the main loop counts its turns in another; the snapshot is taken
// in the main loop with interrupts on, so an interrupt can come due while a launcher runs
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<handler
        sta $fffe
        lda #>handler
        sta $ffff
        lda #$7f
        sta $dc0d
        lda #$01
        sta $d01a
        lda #$80
        sta $d012
        cli
loop:   inc turns
        jmp loop
handler:
        pha
        inc entries
        lda #$ff
        sta $d019
        pla
        rti
turns:  .byte 0
entries: .byte 0
