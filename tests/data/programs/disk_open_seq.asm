// disk_open_seq: a boot program that opens a level file by a constant name and reads it byte
// by byte (OPEN, CHKIN, CHRIN): the file is data read, never loaded into memory as a whole.
BasicUpstart2(start)
start:  lda #2
        ldx #8
        ldy #2
        jsr $ffba               // SETLFS
        lda #5
        ldx #<name
        ldy #>name
        jsr $ffbd               // SETNAM
        jsr $ffc0               // OPEN
        ldx #2
        jsr $ffc6               // CHKIN
        jsr $ffcf               // CHRIN
        sta $0400
loop:   jmp loop
        .encoding "petscii_upper"
name:   .text "LVL01"
