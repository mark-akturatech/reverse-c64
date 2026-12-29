// idioms: a cell filled from a table whose first word already points into an instruction and
// whose index nothing bounds: no state machine, an open question
BasicUpstart2(start)
start:  ldx $dc01
        lda tbl,x
        sta cell
        lda tbl+1,x
        sta cell+1
        jsr go
        rts
go:     jmp (cell)
cell:   .word 0
tbl:    .word start+1, start+1
