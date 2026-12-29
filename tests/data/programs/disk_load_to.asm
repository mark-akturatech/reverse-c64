// disk_load_to: a boot program that loads "CODE" with secondary address 0, so the KERNAL puts
// it at X/Y ($C000) whatever the file's own address, then jumps there.
BasicUpstart2(start)
start:  lda #1
        ldx #8
        ldy #0
        jsr $ffba               // SETLFS
        lda #4
        ldx #<name
        ldy #>name
        jsr $ffbd               // SETNAM
        lda #0
        ldx #$00
        ldy #$c0
        jsr $ffd5               // LOAD to $C000
        jmp $c000
        .encoding "petscii_upper"
name:   .text "CODE"
