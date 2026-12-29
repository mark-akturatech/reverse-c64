// trace: start-up code that installs a vector and is then written over (a buffer from then
// on) through an index the analysis does not know; the run sees the write, the stores do not
BasicUpstart2(start)
start:  lda #<tick
        sta $0334
        lda #>tick
        sta $0335
        ldx $dc01          // $FF with no key down
        lda #$00
        sta start-$fe,x    // the operand of the first instruction, once it has run
        jmp ($0334)
tick:   inc $d020
        rts
