// data-static-faults D1: two tables of handler words, each loaded into a cell by one routine
// and jumped through by another with an index nothing bounds. The second table lies right
// before code only the first table's last entry enters (`chase`), whose first bytes read as the
// address of a handler: the second table ends before that code, not one word into it.
BasicUpstart2(start)
start:  jsr pick_a
        jsr go_a
        jsr pick_b
        jsr go_b
        rts
pick_a: lda $c100
        asl
        tay
        lda tab_a,y
        sta $f7
        lda tab_a+1,y
        sta $f8
        rts
go_a:   jmp ($00f7)
pick_b: lda $c101
        asl
        tay
        lda tab_b,y
        sta $f9
        lda tab_b+1,y
        sta $fa
        rts
go_b:   jmp ($00f9)
        .fill $08a2-*, 0
h1:     inc $d020
        rts
h2:     inc $d021
        rts
tab_a:  .word h1, h2, chase
tab_b:  .word h2, h1
chase:  ldx #$08                // (bytes $a2 $08: the word $08a2, the address of h1)
        stx $d020
        rts
