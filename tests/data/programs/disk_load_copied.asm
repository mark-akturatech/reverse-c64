// disk_load_copied: the loading code and its file name are copied to $C000 and run there, so
// the name's bytes are not in the image at the pointer SETNAM gets: they are the copy's.
BasicUpstart2(start)
start:  ldx #0
copy:   lda payload,x
        sta $c000,x
        inx
        cpx #end - payload
        bne copy
        jmp $c000
payload:
.pseudopc $c000 {
        lda #1
        ldx #8
        ldy #1
        jsr $ffba               // SETLFS
        lda #4
        ldx #<name
        ldy #>name
        jsr $ffbd               // SETNAM
        lda #0
        jsr $ffd5               // LOAD
loop:   jmp loop
        .encoding "petscii_upper"
name:   .text "PART"
}
end:
