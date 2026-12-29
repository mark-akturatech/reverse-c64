// A raster interrupt beside CIA 1's timer interrupt (the KERNAL's, left enabled), through the
// hardware vector with the KERNAL banked out: the handler acks a raster interrupt and returns,
// and treats any other one as the KERNAL's $EA31 would, with a keyboard read. The main loop
// waits for F7's row.
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #$01
        sta $d01a
        lda #$fb
        sta $d012
        cli
loop:   lda row
        cmp #$f7                // F7: column 0, row 3
        bne loop
done:   inc $d020
        jmp done
irq:    pha
        lda $d019
        and #$01
        beq timer
        sta $d019
        inc $d021
        pla
        rti
timer:  lda #$fe                // column 0
        sta $dc00
        lda $dc01
        sta row
        lda $dc0d               // (acknowledged, as the KERNAL does at $EA7E)
        pla
        rti
row:    .byte $ff
