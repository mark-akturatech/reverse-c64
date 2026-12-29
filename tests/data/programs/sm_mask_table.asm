// idioms: `AND #$0F / ASL` indexes an 8-entry word table; the mask allows 16, and what follows
// the table is not a table entry (its first word points into an instruction)
BasicUpstart2(start)
start:  lda $dc01
        and #$0f
        asl
        tax
        lda tbl,x
        sta cell
        lda tbl+1,x
        sta cell+1
        jsr go
        rts
go:     jmp (cell)
h0:     inc $d020
        rts
h1:     inc $d021
        rts
h2:     dec $d020
        rts
h3:     dec $d021
        rts
cell:   .word 0
tbl:    .word h0, h1, h2, h3, h0, h1, h2, h3
after:  .word start+1, $1234, $ffff, $0000
        .fill 24, $55
