// call arguments: a callee whose loop leaves by a jump into another routine, which steps the
// index and jumps back into the loop (the shape of a shared loop tail): the read in the loop
// sees index 0 and 1, so its addresses are `tab` and `tab+1`, never `tab` alone
BasicUpstart2(start)
start:  jsr scan
        jsr step
        rts
scan:   ldx #0
loop:   lda tab,x
        sta $0400,x
        jmp step
step:   inx
        cpx #2
        bne loop
        rts
tab:    .byte 1, 2
