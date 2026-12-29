// data-static-faults D2: tables a pointer is loaded from, and the data read through it.
// `print` reads a message through a word table with an index nothing bounds (bit 7 ends a
// message); `pick` loads a pointer from low and high columns (used in another routine) and
// `play` loads it from them and reads a stream through it into the SID; `slot` loads a pointer from a word table of variable addresses, inside the
// 2K the VIC reads its charset from, and `bump` uses it. Every message and stream counts as
// read, and the tables are tables of addresses, not glyphs.
BasicUpstart2(start)
start:  lda #$18
        sta $d018
        lda $c100
        ldx #$00
        jsr print
        jsr pick
        jsr play
        jsr slot
        jsr bump
        rts
        * = $2000 "code"
cells:  .word $c000, $c010
print:  asl
        tay
        lda messages,y
        sta $fb
        lda messages+1,y
        sta $fc
        ldy #$00
ploop:  lda ($fb),y
        bmi pdone
        sta $0400,x
        inx
        iny
        jmp ploop
pdone:  rts
pick:   ldy $c101
        lda streams_lo,y
        sta $fd
        lda streams_hi,y
        sta $fe
        rts
play:   ldy $c101
        lda streams_lo,y
        sta $fd
        lda streams_hi,y
        sta $fe
        ldy $c102
        lda ($fd),y
        sta $d400
        rts
slot:   lda $c103
        asl
        tay
        lda cells,y
        sta $f7
        lda cells+1,y
        sta $f8
        rts
bump:   ldy #$00
        lda ($f7),y
        clc
        adc #$01
        sta ($f7),y
        rts
        * = $3000 "data"
messages: .word m_one, m_two, m_three
streams_lo: .byte <s_one, <s_two, <s_three
streams_hi: .byte >s_one, >s_two, >s_three
m_one:  .byte $01, $02, $83
m_two:  .byte $04, $85
m_three: .byte $06, $07, $08, $89
s_one:  .byte $10, $20, $30, $ff
s_two:  .byte $11, $21, $ff
s_three: .byte $12, $22, $32, $42, $ff
