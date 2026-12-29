// a word table of three routines indexed by Y = X * 2 (`txa`, `asl`, `tay`) where nothing bounds
// X (it comes from a cell), and beside it a second table the same code indexes with the same Y
// (`regs`, SID voice addresses); after that the words of a third table that point at `main_only`.
// The first table's bound is the start of its parallel table: three entries, not a guess that runs
// on into the SID addresses and `main_only`.
BasicUpstart2(start)
start:  ldx $02
        txa
        asl
        tay
        lda fns,y
        sta ptr
        lda fns+1,y
        sta ptr+1
        lda regs,y
        sta $fb
        lda regs+1,y
        sta $fc
        jsr go
        jsr main_only
        jmp start
go:     jmp (ptr)
f1:     inc $0400
        rts
f2:     inc $0401
        rts
f3:     inc $0402
        rts
main_only:
        lda $0403
        sta $0404
        rts
fns:    .word f1, f2, f3
regs:   .word $d400, $d407, $d40e
more:   .word main_only, main_only
ptr:    .word 0
