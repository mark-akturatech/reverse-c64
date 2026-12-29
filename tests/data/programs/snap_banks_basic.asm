// snapshot: the program sits at $8000 and banks BASIC out in its init, then calls code that
// lives in the RAM under BASIC at $A000; the rest of memory is filler the program never uses
* = $8000
start:  lda $01
        and #$fe          // BASIC out: RAM at $A000-$BFFF
        sta $01
        jsr under
        jmp start
* = $a000
under:  lda table,x
        sta $d020
        rts
table:  .byte 1, 2, 3, 4
