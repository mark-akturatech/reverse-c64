// probe tests: the sandbox runs `start`, which calls `count` (X up to 10, each kept in
// `counter`) and returns
BasicUpstart2(start)
start:  jsr count
        rts
count:  ldx #0
next:   inx
        stx counter
        cpx #10
        bne next
        rts
counter: .byte 0
