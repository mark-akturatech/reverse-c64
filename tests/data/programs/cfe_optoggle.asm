// A JMP whose opcode byte is stored $4C or $2C (JMP or BIT): with every stored opcode known,
// both decodes are proven, and both successors.
BasicUpstart2(start)
start:  lda $dc00
        and #1
        beq off
        lda #$4c
        bne set
off:    lda #$2c
set:    sta patch
patch:  jmp away
        inc $d021
        jmp start
away:   inc $d020
        jmp start
