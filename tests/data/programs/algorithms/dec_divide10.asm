// KB snippet text-output/convert-16-bit-value-to-five-decimal-digits-by-repeated-divi,
// converted to KickAssembler (label colons, an `rts` after it). Harness: the value in X/Y,
// `clearbuffer` (named by the snippet, not shown) as an `rts`, the buffer.
.label temp20 = $fb
.label temp21 = $fc
BasicUpstart2(start)
start:  ldx #$39
        ldy #$30
        jsr printnum
        rts
clearbuffer:
        rts
printnum:
stx temp20
sty temp21
jsr clearbuffer
ldy #5				// were in buffer to store number image
_LOOP:
lda #00				// **** DO 16 bit divide ****
ldx #16				// 16-bit number
_loop0:
asl temp20			// shift one bit position towards the "left"
rol temp21 		  	// Shift next-to-least-significant byte with carry
rol				// Shift next-to-least-significant byte with carry
cmp #10 			// 8-bit number must be 10 to show a 16 bit number
bcc _loop2			// 10>a
sbc #10				// 8-bit number must be 10 to show a 16 bit number
inc temp20
_loop2:
dex				//
bne _loop0			// IF NOT ZERO **** STOP 16 bit divide ****

clc				// move left one position for next number to be save
adc #48			        // 0 plus 48 = zero to nine ancii number
sta stringbuffer,y	        // store it
dey				// next memory address in buffer
cpy #0
bne _LOOP			// no more number to convert
rts
stringbuffer: .fill 6, 0
