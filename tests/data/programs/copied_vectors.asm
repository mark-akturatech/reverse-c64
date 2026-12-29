// vector_tracking: a loop copies a table of routine addresses into RAM, then each routine is
// reached by JMP through its copied cell: the value is the source word, not every byte pairing
BasicUpstart2(start)
        .const list = $0334
start:  ldx #5
copy:   lda source,x
        sta list,x
        dex
        bpl copy
        jsr first
        jsr second
        rts
first:  jmp (list)
second: jmp (list+2)
source: .word one, two, three
one:    inc $d020
        rts
two:    inc $d021
        rts
three:  dec $d020
        rts
