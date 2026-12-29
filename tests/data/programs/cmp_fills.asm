// behaviour comparison: RAM holding runs of one value that nothing reads or writes (fill
// extents; two side by side with different values), the last 24 cells of colour RAM (past
// the 1000 the screen shows) set by the program, and a main loop that counts; no interrupt
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        ldx #23
tail:   txa
        sta $dbe8,x
        dex
        bpl tail
main:   inc count
        jmp main
count:  .byte 0
runs:   .fill 40, $20
        .fill 40, $00
        .fill 40, $55
