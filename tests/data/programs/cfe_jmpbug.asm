// JMP ($10FF) reads its high byte from $1000 (the 6502's page wrap): the target is t1, not t2.
// (control-flow-edges regression)
BasicUpstart2(start)
start:  lda #<t1
        sta $10ff
        lda #>t1
        sta $1000
        lda #>t2
        sta $1100
        jmp ($10ff)
t1:     inc $d020
        jmp t1
t2:     inc $d021
        jmp t2
