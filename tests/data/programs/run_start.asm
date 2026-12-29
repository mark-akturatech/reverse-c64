// make_snaps: a BASIC program whose SYS line starts the code. A start snapshot of it must hold
// what RUN leaves: the KERNAL's tape buffer pointer and the BASIC text pointers, the PC at the
// SYS address and SP below the BASIC interpreter's frames
BasicUpstart2(start)
start:  lda #$00
        tay
        sta ($b2),y
        rts
