// vic_layout: $D018 from a table under an index nothing bounds, then a store to $D011 that
// holds it; a run can see what the first store gives (tests add a hand-made trace)
BasicUpstart2(start)
start:  ldx $dc01
        lda table,x
        sta $d018
        lda #$1b
        sta $d011
        rts
table:  .byte $15, $18, $1a
*=$2000
glyphs: .fill 64, i
