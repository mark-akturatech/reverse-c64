// disk_autostart: a boot file loaded with LOAD"*",8,1 at $02A7 whose bytes run on over the RAM
// vectors and put `start` into IMAIN ($0302): BASIC's main loop jumps there after the load, so
// the program starts with no SYS line. The other vectors it covers keep the KERNAL's values.
*= $02a7 "boot"
start:  sei
        lda #$83
        sta $0302               // put IMAIN back, as such loaders do
        lda #$a4
        sta $0303
        cli
loop:   inc $d020
        jmp loop
        .fill $0300 - *, 0
        .word $e38b             // IERROR (the KERNAL's own)
        .word start             // IMAIN: the autostart
        .word $a57c             // ICRNCH (the KERNAL's own)
