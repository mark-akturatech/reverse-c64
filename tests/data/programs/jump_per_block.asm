// vector_tracking: two dispatches share the cell `vec` but each fills it from its own table and
// jumps itself; a table pairs only with the jump its stores reach, and an index that is any even
// number (TXA / ASL / TAY with X unknown) is not proof of which entries are used
BasicUpstart2(start)
        .const vec = $fb
start:  ldy #0
        lda tab_a,y
        sta vec
        lda tab_a+1,y
        sta vec+1
        jmp (vec)
other:  txa                  // X unknown here: Y is any even number
        asl
        tay
        lda tab_b,y
        sta vec
        lda tab_b+1,y
        sta vec+1
        jmp (vec)
tab_a:  .word one
tab_b:  .word two, three
one:    jsr $ffe4
        tax
        jmp other
two:    inc $d020
        rts
three:  dec $d020
        rts
