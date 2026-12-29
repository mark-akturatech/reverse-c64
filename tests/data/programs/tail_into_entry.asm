// machine state: a routine whose path falls into another routine's entry (`tail`, also called
// on its own) returns through that routine: what the path stored before it fell in (`flag`)
// comes back to the caller.
BasicUpstart2(start)
start:  lda #0
        sta flag
loop:   jsr sub
shown:  lda flag
        sta $d020
        jsr tail
        jmp loop
sub:    lda flag
        beq first
        jmp tail
first:  lda #1
        sta flag
        jsr other
tail:   inc $d021
        rts
other:  rts
flag:   .byte 0
