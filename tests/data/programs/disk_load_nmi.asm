// disk_load_nmi: an NMI handler that changes A and does not restore it may come between the
// LDA and the SETNAM call, so the state gives A up; the call's own block still sets A = 4.
BasicUpstart2(start)
start:  sei
        lda #<nmi
        sta $0318
        lda #>nmi
        sta $0319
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
nmi:    lda $dd0d
        inc $d020
        rti
        .encoding "petscii_upper"
name:   .text "PART"
