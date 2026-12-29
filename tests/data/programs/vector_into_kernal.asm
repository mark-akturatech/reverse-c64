// The IRQ vector $0314 set to a KERNAL address ($EA7E, the end of the KERNAL's own handler)
// while the program also banks the KERNAL out (play-sessions 1.3). The KERNAL jumps through
// $0314, so it is mapped whenever the vector is taken: $EA7E is the ROM, and the RAM under it
// (here a jump into the charset at `chars`) is never code.
* = $c000
start:  sei
        lda #$35
        sta $01
        lda under
        sta $02
        lda #$37
        sta $01
        lda #<$ea7e
        sta $0314
        lda #>$ea7e
        sta $0315
        cli
loop:   jmp loop
under:  .byte 0
* = $4800 "charset"
chars:  .byte $55, $00, $aa, $00, $55, $00, $aa, $00
* = $ea7e "ram under the kernal"
        jmp chars
