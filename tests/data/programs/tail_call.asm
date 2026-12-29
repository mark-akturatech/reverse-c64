// routines: a JMP to another routine's entry is a tail call
BasicUpstart2(start)
start:  jsr outer
        jsr inner
        rts
outer:  lda #5
        jmp inner
inner:  sta $d021
        rts
