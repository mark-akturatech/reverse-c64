// a jump table whose index is known by its bits only (`and #$1e`): the table ends where the first
// routine behind it begins, and the code there is no more of its entries.
BasicUpstart2(start)
start:  lda $d012
        and #$1e
        cmp #$06
        bcs start
        tax
        lda table,x
        sta $fc
        lda table+1,x
        sta $fd
        jmp ($00fc)
table:  .word one, two, three
one:    lda #$41
        sta $bf8d
        jmp start
two:    inc $d020
        jmp start
three:  inc $d021
        jmp start
