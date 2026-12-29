// vector_tracking: two blocks fill the same jump cell from different word tables, then share one
// JMP (vec): every target of both tables is a value of the jump, each target recorded once
BasicUpstart2(start)
        .const vec = $fb
start:  ldx #0
        jsr pick
        ldx #2
        jsr pick
        rts
pick:   cpx #2
        beq second
        lda tab_a,x
        sta vec
        lda tab_a+1,x
        sta vec+1
        jmp go
second: lda tab_b,x
        sta vec
        lda tab_b+1,x
        sta vec+1
go:     jmp (vec)
tab_a:  .word two, one
tab_b:  .word three, two
one:    inc $d020
        rts
two:    inc $d021
        rts
three:  dec $d020
        rts
