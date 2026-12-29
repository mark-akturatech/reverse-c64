// split_screen: the program is a snapshot-like image that holds its own screen: the VIC is
// pointed at $2000 (bank 0, screen base $2000), so the matrix, the 16 spare bytes and the 8
// sprite pointers are all loaded bytes
BasicUpstart2(start)
start:  lda #$84
        sta $d018
        lda #$f0
        sta $23f8
        rts
        * = $2000 "screen"
screen: .fill 1000, mod(i, 40)
        .fill 16, 0
        .fill 8, $80 + i
