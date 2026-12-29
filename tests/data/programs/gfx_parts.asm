// graphics-decode: one set of characters moved by two loops, the second starting with the
// counter the first left at zero; a screen moved as four whole pages, 24 bytes more than it
// has, which run on into three 21-byte shapes copied to a sprite block each; a loop that reads
// a short table only while its counter is inside it
BasicUpstart2(start)
start:  sei
        ldy #0
!:      lda glyphs,y
        sta $2000,y
        lda glyphs+$100,y
        sta $2100,y
        iny
        bne !-
!:      lda glyphs+$200,y
        sta $2200,y
        iny
        cpy #8
        bne !-
        ldy #0
!:      lda cells,y
        sta $0400,y
        lda cells+$100,y
        sta $0500,y
        lda cells+$200,y
        sta $0600,y
        lda cells+$300,y
        sta $0700,y
        iny
        bne !-
!:      lda shapes,y
        sta $3000,y
        lda shapes+21,y
        sta $3040,y
        lda shapes+42,y
        sta $3080,y
        cpy #4
        bcs !skip+
        lda colour,y
        sta $d027,y
!skip:  iny
        cpy #21
        bne !-
        lda #$18
        sta $d018
        lda #$c0
        sta $07f8
        lda #$c1
        sta $07f9
        lda #$c2
        sta $07fa
        lda #7
        sta $d015
!:      jmp !-
colour: .byte 1, 2, 3, 4
glyphs: .fill $208, mod(i * 37 + 1, 256)
cells:  .fill 1000, mod(i, 64)
shapes: .fill 63, mod(i * 11, 256)
after:  .byte 1, 2, 3
