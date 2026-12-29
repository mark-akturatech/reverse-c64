// disk_load_table: a boot program that picks a part's name from tables by an index it reads
// from the keyboard (GETIN), so static analysis cannot tell the name: only that the program's
// text holds three names. Then it loads that part at its own address.
BasicUpstart2(start)
start:  lda #1
        ldx #8
        ldy #1
        jsr $ffba               // SETLFS
        jsr $ffe4               // GETIN: the index
        tax
        lda lens,x
        pha
        ldy hi,x
        lda lo,x
        tax
        pla
        jsr $ffbd               // SETNAM
        lda #0
        jsr $ffd5               // LOAD
        jmp start
lens:   .byte 5, 5, 5
lo:     .byte <n1, <n2, <n3
hi:     .byte >n1, >n2, >n3
        .encoding "petscii_upper"
n1:     .text "PART1"
n2:     .text "PART2"
n3:     .text "PART3"
