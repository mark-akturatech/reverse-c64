// vic_layout: $D018 from a table under an index nothing bounds; a run can see what the store
// gives (tests add a hand-made trace), and the glyphs it selects are loaded at $2000
BasicUpstart2(start)
start:  ldx $dc01
        lda table,x
        sta $d018
        rts
table:  .byte $15, $18, $1a
*=$2000
glyphs: .fill 64, i
