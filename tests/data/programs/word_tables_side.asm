// data-static-faults D1: two tables of handler words side by side, each read with an index
// nothing bounds into its own indirect jump. Each is one table of `.word` entries, and the
// first one ends where the code indexes the second. A third is loaded into a cell by one routine
// and jumped through by another (a table-backed state machine), and ends at the fourth.
BasicUpstart2(start)
start:  jsr one
        jsr two
        jsr pick
        jsr go
        lda $c103
        asl
        tay
        lda fourth,y
        sta $f9
        lda fourth+1,y
        sta $fa
        jmp ($00f9)
one:    lda $c100
        asl
        tay
        lda first,y
        sta $fb
        lda first+1,y
        sta $fc
        jmp ($00fb)
two:    lda $c101
        asl
        tay
        lda second,y
        sta $fd
        lda second+1,y
        sta $fe
        jmp ($00fd)
h1:     inc $d020
        rts
h2:     inc $d021
        rts
h3:     dec $d020
        rts
h4:     dec $d021
        rts
h5:     inc $d022
        rts
pick:   lda $c102
        asl
        tay
        lda third,y
        sta $f7
        lda third+1,y
        sta $f8
        rts
go:     jmp ($00f7)
first:  .word h1, h2, h3
second: .word h4, h5
third:  .word h5, h4, h3
fourth: .word h2, h1
