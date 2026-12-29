// detectors: two shapes on the 64-byte grid that nothing in the code names. Each starts with
// a blank byte after a long run of zeros and ends in a sprite editor's marker byte (bit 7
// multicolour, colour in the low nibble): one set of two, and the padding stops at the grid line
BasicUpstart2(start)
start:  inc $d020
        rts
        .fill $0900 - *, 0
shapes: .for (var s = 0; s < 2; s++) {
            .for (var row = 0; row < 21; row++) .byte 0, (row * 37 + s * 9) & $7e | $18, row
            .byte $82 + s * 9
        }
        .fill 32, $ff
