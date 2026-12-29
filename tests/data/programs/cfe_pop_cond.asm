// `check` returns to its caller when a key is found, else drops its return address and returns
// to its caller's caller: two exits at one RTS, one per stack depth.
BasicUpstart2(start)
start:  jsr look
        inc $d020
        jmp start
look:   jsr check
        inc $d021               // runs when `check` found the key
        rts
check:  ldy #7
lp:     lda $dc01
        cmp tab,y
        beq hit
        dey
        bpl lp
        pla
        pla
hit:    rts
tab:    .byte 1,2,4,8,16,32,64,128
