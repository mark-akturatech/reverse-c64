// idioms: the state index is stored as #0, #3 and #5 by three routines; `set` loads the
// handler from split tables and `run` jumps through the cell
BasicUpstart2(start)
start:  jsr pick0
        jsr run
        jsr pick3
        jsr run
        jsr pick5
        jmp run
pick0:  lda #0
        sta idx
        jmp set
pick3:  lda #3
        sta idx
        jmp set
pick5:  lda #5
        sta idx
set:    ldx idx
        lda lo,x
        sta cell
        lda hi,x
        sta cell+1
        rts
run:    jmp (cell)
h0:     inc $d020
        rts
h1:     inc $d021
        rts
h2:     dec $d020
        rts
h3:     dec $d021
        rts
h4:     inc $0400
        rts
h5:     inc $0401
        rts
idx:    .byte 0
cell:   .word 0
lo:     .byte <h0, <h1, <h2, <h3, <h4, <h5
hi:     .byte >h0, >h1, >h2, >h3, >h4, >h5
