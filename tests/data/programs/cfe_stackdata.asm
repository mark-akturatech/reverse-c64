// The low stack page as a table: `put` stores through an index that is not the stack pointer.
// Its frame is taken as it was (the store is a `stack_write` question), and it returns.
BasicUpstart2(start)
start:  ldx #3
        jsr put
        inc $d020
        jmp start
put:    lda #1
lp:     sta $0142,x
        dex
        bne lp
        rts
