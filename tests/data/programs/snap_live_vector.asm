// snapshot: `jmp ($0334)` whose writers store bytes read from the CIA (unknown), so the
// writers resolve to nothing. The cell's live value in the snapshot points at `left`, which a
// loader might have left there: it is a candidate for a trace, never an entry
* = $0334
vec:    .word left
* = $4000
start:  lda $dc01           // values the analysis cannot know
        sta vec
        lda $dc00
        sta vec+1
        jmp (vec)
* = $5000
left:   inc $d020
        rts
