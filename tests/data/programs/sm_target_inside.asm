// idioms: a writer-set state machine (indices 0, 1, 2) whose third table entry points one
// byte into a proven instruction: a contradiction, not an entry
BasicUpstart2(start)
start:  lda #0
        jsr set
        lda #1
        jsr set
        lda #2
        jsr set
        rts
set:    sta idx
        ldx idx
        lda lo,x
        sta cell
        lda hi,x
        sta cell+1
run:    jmp (cell)
h0:     inc $d020
        rts
h1:     inc $d021
        rts
idx:    .byte 0
cell:   .word 0
lo:     .byte <h0, <h1, <(start+1)
hi:     .byte >h0, >h1, >(start+1)
