// probe tests: a raster IRQ counts frames in `frames` and takes one from `lives` (3) at the 41st;
// the main loop counts in `spins`, reads the raster, and keeps sprite 0 white at 100,80. The
// KERNAL's timer interrupt is turned off, as a raster-only program must on a real machine.
BasicUpstart2(start)
start:  sei
        lda #$7f
        sta $dc0d
        lda #$35
        sta $01
        lda #<irq
        sta $fffe
        lda #>irq
        sta $ffff
        lda #$01
        sta $d01a
        lda #100
        sta $d000
        lda #80
        sta $d001
        lda #$01
        sta $d027
        sta $d015
        lda #sprite/64
        sta $07f8
        cli
loop:   inc spins
        lda $d012
        sta raster
        jmp loop
irq:    pha
        inc frames
        lda frames
        cmp #41
        bne done
        dec lives
done:   lda #$ff
        sta $d019
        pla
        rti
frames: .byte 0
lives:  .byte 3
spins:  .byte 0
raster: .byte 0
        .align $40
sprite: .fill 63, $ff
