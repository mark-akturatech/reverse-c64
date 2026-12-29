// Shared by the program-start examples: a text screen and a wait for a key by the matrix.
.encoding "screencode_upper"
.macro ClearScreen(colour) {
        ldx #0
loop:   lda #$20
        sta $0400,x
        sta $0500,x
        sta $0600,x
        sta $06e8,x
        lda #colour
        sta $d800,x
        sta $d900,x
        sta $da00,x
        sta $dae8,x
        inx
        bne loop
}
.macro Print(row, col, text, len) {
        ldx #0
loop:   lda text,x
        sta $0400 + 40 * row + col,x
        inx
        cpx #len
        bne loop
}
.macro WaitFrame() {
low:    lda $d012
        cmp #$f0
        bne low
high:   lda $d012
        cmp #$f0
        beq high
}
