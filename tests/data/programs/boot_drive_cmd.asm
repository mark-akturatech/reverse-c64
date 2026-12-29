// boot_drive_cmd: a boot program that opens the drive's command channel (OPEN 15,8,15) and
// sends `M-W` with a drive address, a count and 32 bytes of drive code through CHROUT: a fast
// loader's upload, which static analysis does not follow (load-to-run L3).
BasicUpstart2(start)
start:  lda #15
        ldx #8
        ldy #15
        jsr $ffba               // SETLFS 15,8,15
        lda #0
        jsr $ffbd               // SETNAM: no name
        jsr $ffc0               // OPEN
        ldx #15
        jsr $ffc9               // CKOUT: output to channel 15
        ldx #0
send:   lda mw,x
        jsr $ffd2               // CHROUT
        inx
        cpx #mw_end - mw
        bne send
        jsr $ffcc               // CLRCHN
loop:   jmp loop
        .encoding "petscii_upper"
mw:     .text "M-W"
        .byte $00, $05, 32      // drive address $0500, 32 bytes
        .fill 32, $ea
mw_end:
