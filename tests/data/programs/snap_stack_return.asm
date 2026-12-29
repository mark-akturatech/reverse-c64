// stack_entries: a snapshot taken inside `sub`. The stack above SP ($F6) holds a pushed A, the
// return address of the `jsr sub` (the address of its last byte) and a pushed pair that points
// into code but not behind a JSR. Only the first is an entry; without it `main` is never found
* = $01f7
        .byte $07                       // pha in sub
        .byte <(ret - 1), >(ret - 1)    // pushed by the jsr at main
        .byte <(saved - 1), >(saved - 1) // data: no JSR ends at this address
* = $4000
main:   jsr sub
ret:    inc $d020
        jmp main
sub:    pha
inside: lda #1
        sta $d021
        pla
        rts
saved:  dec $d021
        rts
