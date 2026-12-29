// snapshot: proven code calls `sub` with `val` = 5 and `mode` = 7. Three routines nothing
// calls, listed in a table no code reads, become inferred code and reach `sub`: `one` jumps to
// its entry knowing neither, `two` calls it with `mode` = 2, `three` jumps into its middle with
// A = 3. A guess adds the values it knows; what it has no value for stays as proven code has it
* = $4000
start:  lda #5
        sta val
        lda #7
        sta mode
        jsr sub
loop:   inc $d020
        jmp loop
sub:    lda val
mid:    sta $d021
        lda mode
        sta $d022
        rts
* = $3000
one:    lda #1
        sta other
        jmp sub
two:    lda #2
        sta mode
        jsr sub
        rts
three:  lda #3
        sta other
        jmp mid
        .byte 0, 0, 0
table:  .word one, two, three
        .byte 0, 0, 0
val:    .byte 0
mode:   .byte 0
other:  .byte 0
