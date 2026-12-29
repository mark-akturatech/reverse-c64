// behaviour comparison: a loop that stores the raster line to a cell (a timing value) and
// counts its turns in another (not one); no interrupt
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
loop:   lda $d012
        sta seed
        inc turns
        jmp loop
seed:   .byte 0
turns:  .byte 0
