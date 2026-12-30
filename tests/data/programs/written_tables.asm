// Tables whose bytes say nothing as numbers: colors in runs, text in the program's own codes, two
// values in one byte, addresses with an offset, rows that follow a rule; and an index that walks
// the VIC's registers.
.encoding "screencode_upper"
*=$1000
start:  ldy #$20
swap:   lda $d000,y
        cpy #$12                // the raster line
        beq keep
        sta $0400,y
keep:   dey
        bne swap
        ldx #$00
show:   lda words,x
        sta $0500,x
        lda edges,x
        sta $0600,x
        lda runs,x
        sta $0700,x
        lda blocks,x
        sta $0680,x
        inx
        cpx #$0a
        bne show
        lda width
        sec
        sbc #$04                // the gap behind the last one
        sta $0400
        jmp start
words:  .byte $34, $33, $37, $38, $33, $35, $36, $33, $38, $33
edges:  .byte $2a, $38, $6a, $78, $aa, $b8, $ea, $f8, $2a, $38
runs:   .byte $20, $01, $08, $02, $50, $0d, $00, $11, $22, $33
blocks: .byte $31, $51, $80, $40, $02, $77, $13, $19, $55, $61
width:  .byte $30
