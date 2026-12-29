// disk_load_wild: a boot program that loads "PA*" (the CBM wildcard: the first file whose name
// starts PA, in directory order) at its own address.
BasicUpstart2(start)
start:  lda #1
        ldx #8
        ldy #1
        jsr $ffba               // SETLFS
        lda #3
        ldx #<name
        ldy #>name
        jsr $ffbd               // SETNAM
        lda #0
        jsr $ffd5               // LOAD
loop:   jmp loop
        .encoding "petscii_upper"
name:   .text "PA*"
