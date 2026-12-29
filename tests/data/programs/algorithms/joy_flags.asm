// KB snippet joystick/read-joystick-port-2-into-direction-and-fire-flags, converted to
// KickAssembler (label colons, `!+`/`!:` for the anonymous label). Harness: a call per frame
// and the flag bytes.
BasicUpstart2(start)
start:  jsr j2read
        jmp start
j2read: lda #$ff
        sta $dc00               // for proper keyboard scan, with joystick scan
        lda $dc00
        eor #$ff
        sta j2v                 // inverted value and backupped
        and #$0f
        beq !+
        lda #$00                // clear directions
        sta j2u
        sta j2d
        sta j2l
        sta j2r
        lda j2v                 // calculate direction
        lsr
        rol j2u
        lsr
        rol j2d
        lsr
        rol j2l
        lsr
        rol j2r
!:      lda j2v
        and #$10
        sta j2f                 // $10 for fire pressed
        rts
j2v:    .byte 0
j2u:    .byte 0
j2d:    .byte 0
j2l:    .byte 0
j2r:    .byte 0
j2f:    .byte 0
