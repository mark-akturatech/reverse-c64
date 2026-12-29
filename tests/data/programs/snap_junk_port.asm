// snapshot: proven code only ever stores $36 to the port (BASIC out, KERNAL in). Three
// routines nothing calls, listed in a table no code reads, become inferred code; one stores an
// unknown byte to the port. The RAM word under the KERNAL at $FFFE points at data the CPU never
// runs (the KERNAL's vector is what it reads)
* = $4000
start:  lda #1
        sta flag
        lda #$36
        sta $01
loop:   inc $d020
        jmp loop
* = $3000
one:    lda flag
        eor #1
        sta flag
        lda $dc01           // unknown
        sta $01
        rts
two:    lda flag
        asl
        sta flag
        lda #2
        sta $d021
        rts
three:  lda flag
        lsr
        sta flag
        lda #3
        sta $d020
        rts
        .byte 0, 0, 0
table:  .word one, two, three
        .byte 0, 0, 0
flag:   .byte 0
* = $5000
data:   .byte $00, $00, $00, $00
* = $fffe
        .word data
