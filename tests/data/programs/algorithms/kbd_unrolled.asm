// KB snippet keyboard-matrix/unrolled-full-keyboard-matrix-scan-into-zero-page, as written
// (KickAssembler). Harness: a call and the zero-page table's label.
BasicUpstart2(start)
.label ZP_ScanResult = $f0
start:  jsr scan
        rts
scan:
    ldy #%11111110
    ldx #%11111101
    lda #%11111011                               // This reduces the amount of rotations needed.
    sty $dc00                                    // Read from Row #7

    ldy $dc01                                    // The trick is to minimize cycles from here;
    stx $dc00                                    // Read from Row #6
    ldx $dc01
    sta $dc00                                    // Read from Row #5
    sty ZP_ScanResult + 7
    stx ZP_ScanResult + 6
    ldy $dc01
    sty ZP_ScanResult + 5
    rol
    sta $dc00                                    // Read from Row #4
    ldx $dc01
    rol
    sta $dc00                                    // Read from Row #3
    ldy $dc01
    stx ZP_ScanResult + 4
    sty ZP_ScanResult + 3
    rol
    sta $dc00                                    // Read from Row #2
    ldy $dc01
    rol
    sta $dc00                                    // Read from Row #1
    ldx $dc01
    rol
    sta $dc00                                    // Read from Row #0
    lda $dc01                                    // To here!

    sty ZP_ScanResult + 2
    stx ZP_ScanResult + 1
    sta ZP_ScanResult + 0
    rts
