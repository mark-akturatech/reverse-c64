// trace: an RTS dispatch over four routines chosen by joystick 2 (up, down, left, right), under
// a raster interrupt through $FFFE with the KERNAL banked out
BasicUpstart2(start)
start:  sei
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #$7f
        sta $dc0d
        lda #$01
        sta $d01a
        cli
loop:   lda $dc00
        ldx #0
find:   lsr
        bcc go
        inx
        cpx #4
        bne find
        jmp loop
go:     lda hi,x
        pha
        lda lo,x
        pha
        rts
up:     inc $0400
        jmp loop
down:   inc $0401
        jmp loop
left:   inc $0402
        jmp loop
right:  inc $0403
        jmp loop
irq:    pha
        lda #$01
        sta $d019
        inc $d020
        pla
        rti
lo:     .byte <(up-1), <(down-1), <(left-1), <(right-1)
hi:     .byte >(up-1), >(down-1), >(left-1), >(right-1)
