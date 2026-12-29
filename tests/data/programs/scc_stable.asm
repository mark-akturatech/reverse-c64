// routines: main calls two routines, one of which calls a third; `extra` at $C000 is reached
// only when it is given as an entry. Adding it must not rename or change any other routine's
// records (SCCs are named by their smallest member, not their position)
BasicUpstart2(start)
start:  jsr one
        jsr two
        rts
one:    lda #1
        sta $d020
        jsr three
        rts
two:    lda #2
        sta $d021
        rts
three:  inc $d020
        rts
* = $c000
extra:  lda #3
        sta $d020
        jsr three
        rts
