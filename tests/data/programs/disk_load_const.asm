// disk_load_const: a boot program that loads one file by a constant name (SETLFS 1,8,1;
// SETNAM 4,"PART"; LOAD with A = 0: the file's own load address) and starts it at $C000.
BasicUpstart2(start)
start:  lda #1
        ldx #8
        ldy #1
        jsr $ffba               // SETLFS
        lda #4
        ldx #<name
        ldy #>name
        jsr $ffbd               // SETNAM
        lda #0
        jsr $ffd5               // LOAD
        jmp $c000
        .encoding "petscii_upper"
name:   .text "PART"
